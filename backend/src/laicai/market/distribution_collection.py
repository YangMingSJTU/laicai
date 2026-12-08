"""Explicit display-only collection and independently gated background refresh."""

import importlib
import json
import logging
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta

from laicai.platform.safe_logging import configure_safe_logging

# Importing the library does not configure logging or load database/source code.
select = text = insert = Session = INSTRUMENT_ID = Instrument = None
DisclosureRejected = collect = Settings = create_database_engine = None
database_health = PlatformMetadata = None
_RUNTIME = {
    "select": ("sqlalchemy", "select"),
    "text": ("sqlalchemy", "text"),
    "insert": ("sqlalchemy.dialects.postgresql", "insert"),
    "Session": ("sqlalchemy.orm", "Session"),
    "INSTRUMENT_ID": ("laicai.market.distribution_contract", "INSTRUMENT_ID"),
    "Instrument": ("laicai.market.models", "Instrument"),
    "DisclosureRejected": ("laicai.market.providers.sse_distributions", "DisclosureRejected"),
    "collect": ("laicai.market.providers.sse_distributions", "collect_bounded"),
    "Settings": ("laicai.platform.config", "Settings"),
    "create_database_engine": ("laicai.platform.database", "create_database_engine"),
    "database_health": ("laicai.platform.health", "database_health"),
    "PlatformMetadata": ("laicai.platform.models", "PlatformMetadata"),
}

# Only these existing source/preflight diagnoses can be a normal waiting result.
# A merely matching prefix must never make arbitrary exception text printable.
_WAIT_REASONS = frozenset(
    {
        "DISCLOSURE_BATCH_INVALID",
        "DISCLOSURE_CLOCK_REGRESSED",
        "DISCLOSURE_COLLECTION_FAILED",
        "DISCLOSURE_DATABASE_NOT_READY",
        "DISCLOSURE_DOCUMENT_LIMIT",
        "DISCLOSURE_IDENTITY_NOT_REGISTERED",
        "DISCLOSURE_LISTING_CHANGED",
        "DISCLOSURE_LISTING_INVALID",
        "DISCLOSURE_NETWORK_UNAVAILABLE",
        "DISCLOSURE_PDF_INVALID",
        "DISCLOSURE_PDF_UNSUPPORTED",
        "DISCLOSURE_RANGE_NOT_AVAILABLE",
        "DISCLOSURE_REDIRECT_REJECTED",
        "DISCLOSURE_RESPONSE_REJECTED",
        "DISCLOSURE_RESPONSE_TOO_LARGE",
        "DISCLOSURE_REVIEW_PERIOD_EXPIRED",
        "DISCLOSURE_SOURCE_DISABLED",
        "DISCLOSURE_TEMPLATE_UNSUPPORTED",
        "DISCLOSURE_TIMEOUT",
        "DISCLOSURE_URL_REJECTED",
    }
)

LOCK = 5103000027
NEXT_KEY = "fund_disclosures_next_check"
REASON_KEY = "fund_disclosures_last_reason"
SUCCESS_KEY = "fund_disclosures_last_success"


def _load_runtime():
    for name, (module, attribute) in _RUNTIME.items():
        if globals()[name] is None:
            globals()[name] = getattr(importlib.import_module(module), attribute)


class _CleanupWitness(logging.Handler):
    """Observe pool-close error severity, never its message or connection repr."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.failed = False

    def emit(self, record):
        self.failed = True


class _Discard:
    """Do not retain arbitrary runtime print output in memory or a file."""

    def write(self, value):
        return len(value)

    def flush(self):
        pass


def _dispose(engine):
    witness = _CleanupWitness()
    logger = None
    try:
        candidate = getattr(getattr(engine, "pool", None), "logger", None)
        # echo-enabled SQLAlchemy pools wrap their actual logging.Logger.
        if not isinstance(candidate, logging.Logger):
            candidate = getattr(candidate, "logger", None)
        if isinstance(candidate, logging.Logger):
            logger = candidate
            logger.addHandler(witness)
    except BaseException:
        witness.failed = True
    try:
        engine.dispose()
    except BaseException:
        witness.failed = True
    finally:
        if logger is not None:
            try:
                logger.removeHandler(witness)
            except BaseException:
                witness.failed = True
        witness.close()
    return not witness.failed


def _metadata(session, key, value):
    session.execute(
        insert(PlatformMetadata)
        .values(key=key, value=value)
        .on_conflict_do_update(index_elements=["key"], set_={"value": value})
    )


def collect_and_publish(engine):
    _load_runtime()
    from laicai.market.distributions import publish

    if database_health(engine).status != "ready":
        raise DisclosureRejected("DISCLOSURE_DATABASE_NOT_READY")
    # Reject a missing/conflicting registered identity before any network call.
    with Session(engine) as session:
        identity = session.get(Instrument, INSTRUMENT_ID)
        if identity is None or (
            identity.symbol,
            identity.venue,
            identity.asset_type,
            identity.currency,
            identity.timezone,
        ) != ("510300", "XSHG", "etf", "CNY", "Asia/Shanghai"):
            raise DisclosureRejected("DISCLOSURE_IDENTITY_NOT_REGISTERED")
        if identity.capabilities.get("distributions", {}).get("status") == "disabled":
            raise DisclosureRejected("DISCLOSURE_SOURCE_DISABLED")
    batch = collect()
    with Session(engine) as session, session.begin():
        result = publish(session, batch)
        _metadata(session, SUCCESS_KEY, batch.received_at.isoformat())
        _metadata(session, REASON_KEY, "DISCLOSURE_RECORDS_ONLY")
    return result


def sweep(engine, *, now):
    """One current Worker calls this only after the dedicated opt-in is set.

    A session lock serializes scans without holding a transaction across HTTP.
    Failures retain the last successful immutable snapshot and back off 15 min.
    """
    _load_runtime()
    if now.utcoffset() is None:
        raise DisclosureRejected("DISCLOSURE_CLOCK_INVALID")
    with engine.connect() as connection:
        locked = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK})
        connection.commit()
        if not locked:
            return {"status": "busy"}
        try:
            with Session(connection) as session:
                due = session.scalar(
                    select(PlatformMetadata.value).where(PlatformMetadata.key == NEXT_KEY)
                )
                if due:
                    try:
                        parsed = datetime.fromisoformat(due)
                    except (ValueError, TypeError):
                        raise DisclosureRejected("DISCLOSURE_SCHEDULE_INVALID") from None
                    if parsed.utcoffset() is None:
                        raise DisclosureRejected("DISCLOSURE_SCHEDULE_INVALID")
                    if now < parsed:
                        return {"status": "not_due"}
            # Persist retry time first, so a process death cannot produce a tight loop.
            with Session(connection) as session, session.begin():
                _metadata(session, NEXT_KEY, (now + timedelta(minutes=15)).isoformat())
            try:
                result = collect_and_publish(engine)
            except DisclosureRejected as error:
                with Session(connection) as session, session.begin():
                    _metadata(session, REASON_KEY, str(error))
                return {"status": "waiting", "reason_code": str(error)}
            with Session(connection) as session, session.begin():
                _metadata(session, NEXT_KEY, (now + timedelta(hours=12)).isoformat())
            return {"status": "published", **result}
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK})
            connection.commit()


def _public_result(result):
    if type(result) is not dict or any(type(key) is not str for key in result):
        raise ValueError
    status = result.get("status")
    if type(status) is not str:
        raise ValueError
    if status in {"busy", "not_due"} and set(result) == {"status"}:
        return result
    if (
        status == "waiting"
        and set(result) == {"status", "reason_code"}
        and type(result["reason_code"]) is str
        and result["reason_code"] in _WAIT_REASONS
    ):
        return result
    if (
        status == "published"
        and set(result) == {"status", "snapshot_id", "created"}
        and type(result["snapshot_id"]) is str
        and re.fullmatch(r"[0-9a-f]{64}", result["snapshot_id"])
        and type(result["created"]) is bool
    ):
        return result
    raise ValueError


def _error(status, reason):
    print(json.dumps({"status": status, "reason_code": reason}, sort_keys=True), file=sys.stderr)


def main(argv=None):
    try:
        configure_safe_logging(stream=sys.stderr)
    except BaseException:
        _error("unconfirmed", "DISCLOSURE_LOGGING_UNAVAILABLE")
        return 1
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if any(type(value) is not str for value in args):
            raise ValueError
    except BaseException:
        _error("rejected", "DISCLOSURE_COMMAND_REQUIRED")
        return 2
    if args == ["--help"]:
        print("Usage: python -m laicai.market.distribution_collection --once")
        return 0
    if args != ["--once"]:
        _error("rejected", "DISCLOSURE_COMMAND_REQUIRED")
        return 2

    engine = None
    result = None
    status = "unconfirmed"
    code = 1
    reason = "DISCLOSURE_COLLECTION_UNCONFIRMED"
    # The logging handler already owns the original stderr. Arbitrary Python
    # print output from runtime imports, drivers or cleanup is not a protocol.
    with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
        try:
            _load_runtime()
            settings = Settings()
            if settings.fund_distributions_enabled is not True:
                status, reason, code = "rejected", "DISCLOSURE_COLLECTION_DISABLED", 2
            else:
                engine = create_database_engine(settings)
                result = _public_result(sweep(engine, now=datetime.now(UTC)))
        except BaseException:
            # The sweep may already have committed. Never infer a rollback from
            # a lost result or render exception text, args or custom repr.
            pass
        finally:
            if engine is not None:
                try:
                    closed = _dispose(engine) is True
                except BaseException:
                    closed = False
                if not closed:
                    # Preserve an original unknown over secondary cleanup.
                    if result is not None:
                        reason = "DISCLOSURE_CLEANUP_UNCONFIRMED"
                    result = None
    if result is None:
        _error(status, reason)
        return code
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
