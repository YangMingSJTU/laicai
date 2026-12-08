"""One default-off issuer evidence publication, without migration or scheduling."""

import importlib
import json
import logging
import re
import sys
from contextlib import redirect_stderr, redirect_stdout

from laicai.platform.safe_logging import configure_safe_logging


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


class _CleanupWitness(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.failed = False

    def emit(self, _record):
        self.failed = True


def _run():
    settings = importlib.import_module("laicai.platform.config").Settings()
    settings.require_database_url()
    if settings.stock_cash_evidence_enabled is not True:
        raise ValueError("STOCK_CASH_EVIDENCE_DISABLED")
    create_engine = importlib.import_module("laicai.platform.database").create_database_engine
    health = importlib.import_module("laicai.platform.health").database_health
    collect = importlib.import_module(
        "laicai.market.providers.moutai_cash_evidence_collection"
    ).collect_bounded
    assemble = importlib.import_module("laicai.market.stock_cash_evidence_contract").assemble
    publish = importlib.import_module("laicai.market.stock_cash_evidence_store").publish
    session_type = importlib.import_module("sqlalchemy.orm").Session
    engine = create_engine(settings)
    witness = _CleanupWitness()
    logger = primary = result = None
    try:
        candidate = getattr(getattr(engine, "pool", None), "logger", None)
        if not isinstance(candidate, logging.Logger):
            candidate = getattr(candidate, "logger", None)
        if not isinstance(candidate, logging.Logger):
            raise ValueError("STOCK_CASH_EVIDENCE_UNCONFIRMED")
        logger = candidate
        logger.addHandler(witness)
        if health(engine).status != "ready" or witness.failed:
            raise ValueError("STOCK_CASH_EVIDENCE_UNCONFIRMED")
        # The health connection has closed. No ORM session spans source IO.
        batch = assemble(collect())
        with session_type(engine) as session:
            try:
                with session.begin():
                    try:
                        result = publish(session, batch)
                    except BaseException as error:
                        primary = error
                        raise
            except BaseException as error:
                if primary is None:
                    primary = error
                raise
    except BaseException as error:
        if primary is None:
            primary = error
    finally:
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
        raise ValueError("STOCK_CASH_EVIDENCE_UNCONFIRMED")
    return result


def _public_result(value):
    if (
        type(value) is not dict
        or set(value) != {"snapshot_id", "receipt_id", "snapshot_created", "receipt_created"}
        or any(
            type(value[k]) is not str or re.fullmatch(r"[0-9a-f]{64}", value[k]) is None
            for k in ("snapshot_id", "receipt_id")
        )
        or any(type(value[k]) is not bool for k in ("snapshot_created", "receipt_created"))
    ):
        raise ValueError("STOCK_CASH_EVIDENCE_UNCONFIRMED")
    return {"status": "stored_evidence", **value}


def main(argv=None):
    try:
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            configure_safe_logging(stream=sys.__stderr__)
    except BaseException:
        print('{"status":"unconfirmed","reason_code":"STOCK_CASH_EVIDENCE_UNCONFIRMED"}')
        return 1
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if args == ["--help"]:
            print(
                "Usage: python -m laicai.market.stock_cash_evidence_cli collect --display-only\n"
                "Requires LAICAI_STOCK_CASH_EVIDENCE_ENABLED=1 and a current database.\n"
                "No migration, Worker schedule, cash posting or TTM permission."
            )
            return 0
        if args != ["collect", "--display-only"]:
            print('{"status":"rejected","reason_code":"STOCK_CASH_EVIDENCE_ARGUMENTS_INVALID"}')
            return 2
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            result = _public_result(_run())
        print(json.dumps(result))
        return 0
    except BaseException as error:
        print('{"status":"unconfirmed","reason_code":"STOCK_CASH_EVIDENCE_UNCONFIRMED"}')
        return 130 if isinstance(error, KeyboardInterrupt) else 1


if __name__ == "__main__":
    raise SystemExit(main())
