"""One explicit reference collection; no migrations, scheduler or automatic retries."""

import importlib
import json
import logging
import sys
from contextlib import redirect_stderr, redirect_stdout

from laicai.platform.safe_logging import configure_safe_logging


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


class _CleanupWitness(logging.Handler):
    """Observe only pool failure severity, never message/arguments/exception text."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.failed = False

    def emit(self, record):
        self.failed = True


def _run():
    settings_type = importlib.import_module("laicai.platform.config").Settings
    create_engine = importlib.import_module("laicai.platform.database").create_database_engine
    health = importlib.import_module("laicai.platform.health").database_health
    collect = importlib.import_module(
        "laicai.market.exchange_schedule_collection"
    ).collect_reference
    store = importlib.import_module(
        "laicai.market.exchange_schedule_store"
    ).store_schedule_reference
    session_type = importlib.import_module("sqlalchemy.orm").Session
    settings = settings_type()
    # Reject an absent/invalid configured target before any external collection.
    settings.require_database_url()
    engine = create_engine(settings)
    witness = _CleanupWitness()
    logger = None
    primary = None
    evidence_id = None
    try:
        candidate = getattr(getattr(engine, "pool", None), "logger", None)
        if not isinstance(candidate, logging.Logger):
            candidate = getattr(candidate, "logger", None)
        if not isinstance(candidate, logging.Logger):
            raise ValueError("SESSION_REFERENCE_UNCONFIRMED")
        logger = candidate
        logger.addHandler(witness)
        if health(engine).status != "ready":
            raise ValueError()
        if witness.failed:
            raise ValueError("SESSION_REFERENCE_UNCONFIRMED")
        payload = collect()
        with session_type(engine) as session:
            try:
                with session.begin():
                    try:
                        evidence_id = store(session, payload)
                    except BaseException as error:
                        primary = error
                        raise
            except BaseException as error:
                # Capture body/transaction failure before Session teardown can
                # replace it with a later rollback/connection-close exception.
                if primary is None:
                    primary = error
                raise
    except BaseException as error:
        if primary is None:
            primary = error
    finally:
        # Cleanup failure is not a successful registration or a claimed rollback.
        try:
            engine.dispose()
        except BaseException as error:
            if primary is None:
                primary = error
        if logger is not None:
            try:
                logger.removeHandler(witness)
            except BaseException as error:
                if primary is None:
                    primary = error
        try:
            witness.close()
        except BaseException as error:
            if primary is None:
                primary = error
    if primary is not None:
        raise primary from None
    if witness.failed:
        raise ValueError("SESSION_REFERENCE_UNCONFIRMED")
    # No success until transaction, Session, pool cleanup and witness removal.
    return evidence_id


def main(argv=None):
    try:
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            configure_safe_logging(stream=sys.__stderr__)
    except BaseException:
        print('{"status":"unconfirmed","reason_code":"SESSION_REFERENCE_UNCONFIRMED"}')
        return 1
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if args == ["--help"]:
            print(
                "Usage: python -m laicai.market.exchange_schedule_cli collect --reference-only\n"
                "Collect four pinned SSE originals into the configured current database.\n"
                "No migration, opening confirmation, simulation permission or scheduler."
            )
            return 0
        if args != ["collect", "--reference-only"]:
            print('{"status":"rejected","reason_code":"SESSION_REFERENCE_ARGUMENTS_INVALID"}')
            return 2
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            evidence_id = _run()
        if (
            type(evidence_id) is not str
            or len(evidence_id) != 64
            or any(char not in "0123456789abcdef" for char in evidence_id)
        ):
            raise ValueError()
        print(json.dumps({"status": "stored_reference", "evidence_id": evidence_id}))
        return 0
    except BaseException as error:
        print('{"status":"unconfirmed","reason_code":"SESSION_REFERENCE_UNCONFIRMED"}')
        return 130 if isinstance(error, KeyboardInterrupt) else 1


if __name__ == "__main__":
    raise SystemExit(main())
