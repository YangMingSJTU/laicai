"""Explicit default-off stock-share collection; no migration, scheduling or finance."""

import importlib
import io
import json
import logging
import re
import sys
from contextlib import contextmanager, redirect_stderr, redirect_stdout

_CODE = "STOCK_SHARE_EVIDENCE_UNCONFIRMED"
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_HELP = (
    "Usage: python -m laicai.market.stock_share_evidence_cli collect --display-only\n"
    "Requires LAICAI_STOCK_SHARE_EVIDENCE_ENABLED=1 and the current database.\n"
    "No migration, Worker schedule, account permission, current market value or TTM."
)


class StockShareEvidenceCLIUnconfirmed(ValueError):
    def __init__(self):
        self.code = _CODE
        super().__init__(self.code)


class _Discard(io.TextIOBase):
    @property
    def encoding(self):
        return "utf-8"

    def writable(self):
        return True

    def write(self, value):
        return len(value)


class _PoolFailureWitness(logging.Handler):
    """Keep only a failure boolean; never retain a provider/driver log message."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.failed = False
        self.logger = None
        self.attached = False

    def emit(self, _record):
        self.failed = True

    def attach(self, engine):
        candidate = engine.pool.logger
        self.logger = getattr(candidate, "logger", candidate)
        if not isinstance(self.logger, logging.Logger):
            raise StockShareEvidenceCLIUnconfirmed()
        self.attached = True
        self.logger.addHandler(self)
        if self not in self.logger.handlers:
            raise StockShareEvidenceCLIUnconfirmed()

    def finish(self):
        confirmed = self.attached and not self.failed
        try:
            if self.attached:
                self.logger.removeHandler(self)
                confirmed = confirmed and self not in self.logger.handlers
        except BaseException:
            confirmed = False
        finally:
            self.attached = False
            try:
                self.close()
            except BaseException:
                confirmed = False
        return confirmed and not self.failed


@contextmanager
def _retained_context(manager):
    value = manager.__enter__()
    try:
        yield value
    except BaseException as primary:
        try:
            manager.__exit__(type(primary), primary, primary.__traceback__)
        except BaseException:
            pass
        raise
    else:
        manager.__exit__(None, None, None)


def _runtime():
    config = importlib.import_module("laicai.platform.config")
    settings = config.Settings()
    settings.require_database_url()
    if settings.stock_share_evidence_enabled is not True:
        raise StockShareEvidenceCLIUnconfirmed()
    database = importlib.import_module("laicai.platform.database")
    health = importlib.import_module("laicai.platform.health")
    control = importlib.import_module("laicai.platform.local_control")
    storage = importlib.import_module("laicai.market.stock_share_evidence_store")
    contract = importlib.import_module("laicai.market.stock_share_evidence_contract")
    source = importlib.import_module("laicai.market.providers.moutai_share_evidence_collection")
    orm = importlib.import_module("sqlalchemy.orm")
    sql = importlib.import_module("sqlalchemy")
    engine = witness = primary = result = None
    try:
        engine = database.create_database_engine(settings)
        witness = _PoolFailureWitness()
        witness.attach(engine)
        if health.database_health(engine).status != "ready" or witness.failed:
            raise StockShareEvidenceCLIUnconfirmed()
        # Target and shared display withdrawal are checked before source IO.
        # Every preflight session/transaction has exited before collect_bounded.
        with _retained_context(orm.Session(engine)) as session:
            with _retained_context(session.begin()):
                session.execute(
                    sql.text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                )
                session.execute(sql.text("SET LOCAL TIME ZONE 'UTC'"))
                storage.check_target(session, contract.INSTRUMENT_ID)
        batch = contract.make(source.collect_bounded())
        with _retained_context(orm.Session(engine)) as session:
            with _retained_context(session.begin()):
                result = storage.publish(session, batch)
    except BaseException as error:
        primary = error
    finally:
        if engine is not None:
            try:
                closed = control.dispose_checked(engine) is True
            except BaseException:
                closed = False
            try:
                observed = witness is not None and witness.finish() is True
            except BaseException:
                observed = False
            if not (closed and observed) and primary is None:
                primary = StockShareEvidenceCLIUnconfirmed()
    if primary is not None:
        # Preserve the first outcome, including a source child's original
        # unconfirmed-ownership attributes. The shell renders only its fixed
        # diagnostic, never this exception's arbitrary text or code.
        raise primary from None
    if result is None:
        raise StockShareEvidenceCLIUnconfirmed()
    return result


def _public_result(value):
    if (
        type(value) is not dict
        or set(value) != {"snapshot_id", "receipt_id", "snapshot_created", "receipt_created"}
        or any(
            type(value[key]) is not str or not _HASH.fullmatch(value[key])
            for key in ("snapshot_id", "receipt_id")
        )
        or any(type(value[key]) is not bool for key in ("snapshot_created", "receipt_created"))
    ):
        raise StockShareEvidenceCLIUnconfirmed()
    return {"status": "stored_evidence", **value}


def _diagnostic(code, status):
    try:
        print(
            json.dumps({"status": status, "reason_code": code}, separators=(",", ":")),
            file=sys.stderr,
        )
    except BaseException:
        pass


def main(argv=None):
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if args in ([], ["--help"], ["collect", "--help"]):
            print(_HELP)
            return 0
        if args != ["collect", "--display-only"]:
            _diagnostic("STOCK_SHARE_EVIDENCE_ARGUMENTS_REJECTED", "rejected")
            return 2
    except BaseException:
        _diagnostic("STOCK_SHARE_EVIDENCE_ARGUMENTS_REJECTED", "rejected")
        return 2
    try:
        with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
            safe = importlib.import_module("laicai.platform.safe_logging")
            safe.configure_safe_logging(stream=sys.__stderr__)
            result = _public_result(_runtime())
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
        return 0
    except BaseException as error:
        _diagnostic(_CODE, "unconfirmed")
        interrupted = isinstance(error, KeyboardInterrupt) or (
            type(error) is SystemExit and type(error.code) is int and error.code == 130
        )
        return 130 if interrupted else 1


if __name__ == "__main__":
    raise SystemExit(main())
