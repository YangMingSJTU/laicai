"""Current-version ETF collection; network work belongs to the worker only."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.market.baostock_review import (
    CALENDAR_EVIDENCE_HASH,
    CALENDAR_ID,
    NORMALIZATION_VERSION,
    REVIEWED_AT,
    SOURCE_EVIDENCE_HASH,
    SOURCE_ID,
    SOURCE_REFS,
)
from laicai.market.calendars import calendar_from_rows
from laicai.market.capabilities import research_disabled
from laicai.market.catalog import CANDIDATE_ID, candidate_instrument
from laicai.market.models import CalendarSnapshot, Instrument, Observation
from laicai.market.providers.baostock_provider import BaoStockProvider, completed_at
from laicai.market.providers.baostock_transport import BASIC_FIELDS, fetch_metadata_capture
from laicai.market.source_policy import REAL_CALENDAR_APPROVALS, REAL_SOURCE_APPROVALS
from laicai.platform.models import PlatformMetadata
from laicai.platform.research_jobs import PROVIDERS, WindowSpec, create_run
from laicai.research.pipeline import CalendarInput, PipelineRejected, SourceEvidence, digest

ZONE = ZoneInfo("Asia/Shanghai")
REFRESH_INTERVAL = timedelta(hours=12)
MAX_CALENDAR_AGE = timedelta(hours=36)
RETRY_INTERVAL = timedelta(minutes=15)
SCAN_KEY = "market_worker_last_scan"
REASON_KEY = "market_worker_reason"
RETRY_KEY = "market_metadata_retry_at"


def _approval_reason() -> str | None:
    if REAL_SOURCE_APPROVALS.get(SOURCE_ID) != SOURCE_EVIDENCE_HASH:
        return "SOURCE_NOT_VERIFIED"
    if REAL_CALENDAR_APPROVALS.get(CALENDAR_ID) != CALENDAR_EVIDENCE_HASH:
        return "CALENDAR_NOT_APPROVED"
    return None


def source_evidence() -> SourceEvidence:
    return SourceEvidence(
        source_id=SOURCE_ID,
        evidence_hash=SOURCE_EVIDENCE_HASH,
        identity_verified=True,
        usage_verified=True,
        units_verified=True,
        completion_verified=True,
        reviewed_at=datetime.fromisoformat(REVIEWED_AT),
        covered_start=date(2026, 1, 5),
        covered_end=date(2026, 12, 31),
        normalization_version=NORMALIZATION_VERSION,
        currency="CNY",
        evidence_refs=SOURCE_REFS,
    )


def _identity(basic: list[dict[str, str]], now: datetime) -> str:
    if not isinstance(basic, list) or len(basic) != 1:
        raise PipelineRejected("SOURCE_IDENTITY_MISMATCH")
    row = basic[0]
    if (
        not isinstance(row, dict)
        or set(row) != set(BASIC_FIELDS)
        or any(not isinstance(value, str) or len(value) > 128 for value in row.values())
        or row["code"] != "sh.510300"
        or row["type"] != "5"
        or row["status"] != "1"
        or row["outDate"]
        or not row["code_name"].strip()
    ):
        raise PipelineRejected("SOURCE_IDENTITY_MISMATCH")
    try:
        ipo = date.fromisoformat(row["ipoDate"])
        if ipo.isoformat() != row["ipoDate"] or ipo > now.astimezone(ZONE).date():
            raise ValueError
    except ValueError:
        raise PipelineRejected("SOURCE_IDENTITY_MISMATCH") from None
    return row["code_name"]


def _metadata_calendar(metadata: dict, received_at: datetime) -> tuple[str, CalendarInput]:
    """Rebuild the unchanged metadata/calendar seal without database access."""
    if type(received_at) is not datetime or received_at.utcoffset() is None:
        raise PipelineRejected("INVALID_RECEIPT_TIME")
    if not isinstance(metadata, dict) or set(metadata) != {"basic", "calendar"}:
        raise PipelineRejected("SOURCE_RESPONSE_INVALID")
    name = _identity(metadata["basic"], received_at)
    calendar = calendar_from_rows(
        metadata["calendar"],
        now=received_at,
        year=received_at.astimezone(ZONE).year,
        evidence_hash=CALENDAR_EVIDENCE_HASH,
        evidence_refs=(
            "https://www.baostock.com/mainContent?file=StockBasicInfoAPI.md",
            f"sha256:{digest(metadata)}",
        ),
    )
    return name, calendar


def calendar_for_capture(capture) -> CalendarInput:
    """Recompute a new capture's complete calendar; no source or database IO."""
    from laicai.market.calendar_receipt_contract import admit_capture, capture_metadata

    checked = admit_capture(capture)
    _, calendar = _metadata_calendar(capture_metadata(checked), checked.received_at)
    if (checked.request_start, checked.request_end) != (
        calendar.covered_start,
        calendar.covered_end,
    ):
        raise PipelineRejected("INVALID_CALENDAR_EVIDENCE")
    return calendar


def persist_captured_metadata(engine, capture, *, expected_database_identity=None) -> str:
    """Commit a fresh source capture and calendar together, never backfill a receipt."""
    from laicai.market.calendar_receipt_contract import (
        admit_capture,
        capture_id,
        capture_metadata,
    )

    checked = admit_capture(capture)
    persist_metadata(
        engine,
        capture_metadata(checked),
        received_at=checked.received_at,
        capture=checked,
        expected_database_identity=expected_database_identity,
    )
    return capture_id(checked)


def persist_metadata(
    engine, metadata: dict, *, received_at: datetime, capture=None, expected_database_identity=None
) -> CalendarInput:
    """Atomically publish metadata and, only with original capture bytes, a receipt.

    A plain dictionary library call has no transport evidence and creates no
    collection receipt. Normal Worker/CLI collection uses the captured entry.
    """
    reason = _approval_reason()
    if reason:
        raise PipelineRejected(reason)
    name, calendar = _metadata_calendar(metadata, received_at)
    if expected_database_identity is not None:
        from laicai.market.calendar_receipt_target import admit_identity

        if capture is None:
            raise PipelineRejected("INVALID_CALENDAR_EVIDENCE")
        expected_database_identity = admit_identity(expected_database_identity)
    if capture is not None:
        from laicai.market.calendar_receipt_contract import admit_capture, capture_metadata

        capture = admit_capture(capture)
        if (
            capture.received_at != received_at
            or capture_metadata(capture) != metadata
            or calendar_for_capture(capture) != calendar
        ):
            raise PipelineRejected("INVALID_CALENDAR_EVIDENCE")
    capabilities = candidate_instrument().model_dump(mode="json")["capabilities"]
    for capability in ("daily_bars", "research"):
        capabilities[capability] = {
            "status": "available",
            "reason_code": "SOURCE_VERIFIED",
            "reason": "已核验盘后日线来源；最新覆盖与更新状态见行情区。",
        }
    with Session(engine) as session, session.begin():
        if expected_database_identity is not None:
            from sqlalchemy import text

            from laicai.market.calendar_receipt_target import connection_identity
            from laicai.platform.health import SCHEMA_REVISION

            actual_target = connection_identity(
                session,
                (expected_database_identity["database"], expected_database_identity["owner"]),
            )
            revisions = (
                session.execute(text("SELECT version_num FROM public.alembic_version"))
                .scalars()
                .all()
            )
            if actual_target != expected_database_identity or revisions != [SCHEMA_REVISION]:
                raise PipelineRejected("CALENDAR_RECEIPT_TARGET_CHANGED")
        identity = session.scalar(
            select(Instrument).where(Instrument.id == CANDIDATE_ID).with_for_update()
        )
        values = {
            "id": CANDIDATE_ID,
            "symbol": "510300",
            "venue": "XSHG",
            "asset_type": "etf",
            "currency": "CNY",
            "timezone": "Asia/Shanghai",
        }
        if identity is None:
            session.execute(
                insert(Instrument)
                .values(
                    **values, name=name, verification_status="verified", capabilities=capabilities
                )
                .on_conflict_do_nothing()
            )
            identity = session.scalar(
                select(Instrument).where(Instrument.id == CANDIDATE_ID).with_for_update()
            )
        if identity is None or any(
            getattr(identity, key) != value for key, value in values.items()
        ):
            raise PipelineRejected("SOURCE_IDENTITY_MISMATCH")
        identity.name = name
        identity.verification_status = "verified"
        # A verified quote source cannot restore explicitly withdrawn research access.
        if research_disabled(identity):
            capabilities["research"] = dict(identity.capabilities["research"])
        # This collector owns quotes/research only. Independently ingested
        # disclosures and explicit simulation restrictions must survive refresh.
        capabilities.update(
            {
                key: value
                for key, value in identity.capabilities.items()
                if key not in ("daily_bars", "research")
            }
        )
        identity.capabilities = capabilities
        session.execute(
            insert(CalendarSnapshot)
            .values(
                id=digest({"mode": "real", **calendar.model_dump(mode="json")}),
                venue=calendar.venue,
                timezone=calendar.timezone,
                data_mode="real",
                covered_start=calendar.covered_start,
                covered_end=calendar.covered_end,
                as_of=calendar.as_of,
                verified=True,
                sessions=[item.model_dump(mode="json") for item in calendar.sessions],
                evidence=calendar.model_dump(mode="json", exclude={"sessions"}),
            )
            .on_conflict_do_nothing()
        )
        if capture is not None:
            from laicai.market.calendar_receipt_store import store_calendar_receipt

            store_calendar_receipt(session, capture, calendar)
    return calendar


def load_provider(engine, *, now: datetime) -> BaoStockProvider | None:
    """Read a reviewed local snapshot; never call the source from an HTTP request."""
    if engine is None or (
        REAL_SOURCE_APPROVALS.get(SOURCE_ID) != SOURCE_EVIDENCE_HASH
        or REAL_CALENDAR_APPROVALS.get(CALENDAR_ID) != CALENDAR_EVIDENCE_HASH
    ):
        return None
    with Session(engine) as session:
        identity = session.get(Instrument, CANDIDATE_ID)
        if identity is None or (
            identity.verification_status != "verified"
            or identity.symbol != "510300"
            or identity.venue != "XSHG"
            or identity.asset_type != "etf"
            or identity.currency != "CNY"
            or identity.timezone != "Asia/Shanghai"
        ):
            return None
        stored = session.scalar(
            select(CalendarSnapshot)
            .where(
                CalendarSnapshot.data_mode == "real",
                CalendarSnapshot.venue == "XSHG",
                CalendarSnapshot.verified.is_(True),
                CalendarSnapshot.evidence["calendar_id"].astext == CALENDAR_ID,
                CalendarSnapshot.evidence["evidence_hash"].astext == CALENDAR_EVIDENCE_HASH,
            )
            .order_by(CalendarSnapshot.as_of.desc(), CalendarSnapshot.id.desc())
            .limit(1)
        )
        if stored is None:
            return None
        try:
            calendar = CalendarInput.model_validate(
                {**stored.evidence, "sessions": stored.sessions}
            )
        except (ValidationError, ValueError, TypeError):
            raise PipelineRejected("INVALID_CALENDAR_EVIDENCE") from None
        if (
            not calendar.verified
            or calendar.calendar_id != CALENDAR_ID
            or calendar.evidence_hash != CALENDAR_EVIDENCE_HASH
            or any(
                getattr(stored, key) != getattr(calendar, key)
                for key in (
                    "venue",
                    "timezone",
                    "as_of",
                    "covered_start",
                    "covered_end",
                    "verified",
                )
            )
        ):
            raise PipelineRejected("INVALID_CALENDAR_EVIDENCE")
        if stored.id != digest({"mode": "real", **calendar.model_dump(mode="json")}):
            raise PipelineRejected("INVALID_CALENDAR_EVIDENCE")
        # Recheck persisted sessions against the independent reviewed SSE calendar.
        days = {item.trading_date for item in calendar.sessions}
        start = date(2026, 1, 1)
        checked = calendar_from_rows(
            [
                {
                    "calendar_date": (start + timedelta(days=offset)).isoformat(),
                    "is_trading_day": "1" if start + timedelta(days=offset) in days else "0",
                }
                for offset in range(365)
            ],
            now=calendar.as_of,
            year=2026,
            evidence_hash=CALENDAR_EVIDENCE_HASH,
            evidence_refs=calendar.evidence_refs,
        )
        if checked != calendar:
            raise PipelineRejected("INVALID_CALENDAR_EVIDENCE")
    if (
        not calendar.as_of <= now <= calendar.as_of + MAX_CALENDAR_AGE
        or not calendar.covered_start <= now.astimezone(ZONE).date() <= calendar.covered_end
    ):
        raise PipelineRejected("CALENDAR_COVERAGE_EXPIRED")
    return BaoStockProvider(source_evidence(), calendar)


def _metadata_values(session: Session) -> dict[str, str]:
    return dict(
        session.execute(
            select(PlatformMetadata.key, PlatformMetadata.value).where(
                PlatformMetadata.key.in_((SCAN_KEY, REASON_KEY, RETRY_KEY))
            )
        ).all()
    )


def _timestamp(value: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value) if value else None
        return parsed if parsed is not None and parsed.utcoffset() is not None else None
    except ValueError:
        return None


def collection_state(engine, *, enabled: bool, now: datetime) -> dict:
    result = {
        "status": "blocked",
        "reason_code": "COLLECTION_DISABLED" if not enabled else "DATABASE_NOT_CONFIGURED",
        "metadata_as_of": None,
        "worker_last_scan": None,
        "worker_reason": None,
    }
    if not enabled or engine is None:
        return result
    if reason := _approval_reason():
        result["reason_code"] = reason
        return result
    with Session(engine) as session:
        values = _metadata_values(session)
    result.update(
        worker_last_scan=_timestamp(values.get(SCAN_KEY)),
        worker_reason=(
            values.get(REASON_KEY)
            if values.get(REASON_KEY)
            in {"OK", "METADATA_REFRESH_FAILED", "SOURCE_NOT_VERIFIED", "CALENDAR_NOT_APPROVED"}
            else None
        ),
    )
    try:
        provider = load_provider(engine, now=now)
    except PipelineRejected as error:
        result["reason_code"] = error.code
        return result
    if provider is None:
        result["reason_code"] = (
            "METADATA_REFRESH_FAILED"
            if values.get(REASON_KEY) == "METADATA_REFRESH_FAILED"
            else "CALENDAR_NOT_READY"
        )
    else:
        result.update(status="configured", reason_code=None, metadata_as_of=provider.calendar.as_of)
    return result


def _record_scan(engine, now: datetime, reason: str, retry_at: datetime | None) -> None:
    with Session(engine) as session, session.begin():
        for key, value in (
            (SCAN_KEY, now.astimezone(UTC).isoformat()),
            (REASON_KEY, reason),
            (RETRY_KEY, retry_at.astimezone(UTC).isoformat() if retry_at else ""),
        ):
            statement = insert(PlatformMetadata).values(key=key, value=value)
            session.execute(
                statement.on_conflict_do_update(index_elements=["key"], set_={"value": value})
            )


def _initialize(engine, task, provider: BaoStockProvider, *, now: datetime) -> None:
    eligible = [item for item in provider.calendar.sessions if item.close_at <= now]
    if not eligible:
        return
    latest = eligible[-1]
    # During the daily window let the formal job own publication and retries.
    if now < completed_at(latest.trading_date) or (
        latest.close_at + timedelta(minutes=30) <= now <= latest.close_at + timedelta(hours=6)
    ):
        return
    following = next(
        (item for item in provider.calendar.sessions if item.trading_date > latest.trading_date),
        None,
    )
    end = (
        following.close_at - timedelta(seconds=1)
        if following
        else datetime.combine(provider.calendar.covered_end, time(23, 59, 59), ZONE)
    )
    spec = WindowSpec(
        instrument_id=CANDIDATE_ID,
        source_id=provider.source_id,
        source_evidence_hash=provider.source.evidence_hash,
        calendar_id=provider.calendar.calendar_id,
        calendar_evidence_hash=provider.calendar.evidence_hash,
        decision_date=latest.trading_date,
        session_close=latest.close_at,
        window_start=completed_at(latest.trading_date),
        window_end=end,
        kind="initialization",
        request_key="initial-local-observation",
    )
    with Session(engine) as session, session.begin():
        exists = session.scalar(
            select(Observation.id)
            .where(
                Observation.instrument_id == CANDIDATE_ID,
                Observation.kind.in_(("formal", "initialization")),
            )
            .limit(1)
        )
        if exists is None:
            create_run(session, spec, task, now=now)


def sweep(engine, task, *, now: datetime, clock=None) -> None:
    """Refresh metadata at most twice daily; keep source failures on a 15m retry."""
    clock = clock or (lambda: datetime.now(UTC))
    if reason := _approval_reason():
        PROVIDERS.pop(SOURCE_ID, None)
        _record_scan(engine, now, reason, None)
        return
    try:
        provider = load_provider(engine, now=now)
    except PipelineRejected:
        provider = None
    with Session(engine) as session:
        values = _metadata_values(session)
    retry_at = _timestamp(values.get(RETRY_KEY))
    reason = values.get(REASON_KEY, "OK")
    due = provider is None or provider.calendar.as_of + REFRESH_INTERVAL <= now
    if due and (retry_at is None or now >= retry_at):
        try:
            year = now.astimezone(ZONE).year
            if year != 2026:
                raise PipelineRejected("CALENDAR_COVERAGE_EXPIRED")
            capture = fetch_metadata_capture(date(year, 1, 1), date(year, 12, 31))
            received = capture.received_at
            if received < now or clock() < received:
                raise PipelineRejected("INVALID_RECEIPT_TIME")
            persist_captured_metadata(engine, capture)
            calendar = calendar_for_capture(capture)
            provider = BaoStockProvider(source_evidence(), calendar)
            reason, retry_at = "OK", None
            now = received
        except Exception:
            reason, retry_at = "METADATA_REFRESH_FAILED", now + RETRY_INTERVAL
    if provider is None:
        PROVIDERS.pop(SOURCE_ID, None)
    else:
        PROVIDERS[SOURCE_ID] = provider
        _initialize(engine, task, provider, now=now)
    _record_scan(engine, now, reason, retry_at)
