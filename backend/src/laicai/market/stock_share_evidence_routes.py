"""Closed stored share-evidence GET; collection is never part of a request."""

import logging
from contextlib import contextmanager
from threading import get_ident

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from laicai.market import stock_share_evidence_read as reader
from laicai.market import stock_share_evidence_store as storage
from laicai.market.stock_share_evidence_contract import INSTRUMENT_ID
from laicai.platform.health import database_health

router = APIRouter(prefix="/instruments", tags=["stock-share-evidence"])
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


@contextmanager
def retained_context(manager):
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


class _PoolReturnWitness(logging.Handler):
    """Observe only this thread's resets on the request's own shared pool.

    SQLAlchemy can log and swallow a reset failure while returning a connection.
    Pool invalidation/empty checkin directly witness failure even if logging is
    disabled; the optional ERROR observer reads no log text/exception.
    The shared engine is never disposed and unrelated pools/threads are ignored.
    """

    def __init__(self, pool):
        super().__init__(logging.ERROR)
        self.pool = pool
        candidate = pool.logger
        self.logger = getattr(candidate, "logger", candidate)
        self.thread = get_ident()
        self.reset_active = self.failed = self.installed = False
        self.listeners = (
            ("reset", self._reset),
            ("invalidate", self._invalidate),
            ("checkin", self._checkin),
        )

    def _reset(self, *_):
        if get_ident() == self.thread:
            self.reset_active = True

    def _invalidate(self, *_):
        if get_ident() == self.thread and self.reset_active:
            self.failed = True

    def _checkin(self, dbapi_connection, _record):
        if get_ident() == self.thread:
            if self.reset_active and dbapi_connection is None:
                self.failed = True
            self.reset_active = False

    def emit(self, _record):
        if get_ident() == self.thread and self.reset_active:
            self.failed = True

    def attach(self):
        if not isinstance(self.logger, logging.Logger):
            raise RuntimeError("STOCK_SHARE_EVIDENCE_POOL_UNCONFIRMED")
        self.logger.addHandler(self)
        if self not in self.logger.handlers:
            raise RuntimeError("STOCK_SHARE_EVIDENCE_POOL_UNCONFIRMED")
        for name, callback in self.listeners:
            event.listen(self.pool, name, callback)
            if not event.contains(self.pool, name, callback):
                raise RuntimeError("STOCK_SHARE_EVIDENCE_POOL_UNCONFIRMED")
        self.installed = True

    def finish(self):
        confirmed = self.installed and not self.failed
        for name, callback in reversed(self.listeners):
            try:
                if event.contains(self.pool, name, callback):
                    event.remove(self.pool, name, callback)
                if event.contains(self.pool, name, callback):
                    confirmed = False
            except BaseException:
                confirmed = False
        try:
            if self in self.logger.handlers:
                self.logger.removeHandler(self)
            if self in self.logger.handlers:
                confirmed = False
        except BaseException:
            confirmed = False
        try:
            self.close()
        except BaseException:
            confirmed = False
        return confirmed and not self.failed


@contextmanager
def pool_return_scope(engine):
    witness = _PoolReturnWitness(engine.pool)
    body_failed = False
    try:
        witness.attach()
        yield
    except BaseException:
        body_failed = True
        raise
    finally:
        confirmed = witness.finish()
        if not body_failed and not confirmed:
            raise RuntimeError("STOCK_SHARE_EVIDENCE_POOL_UNCONFIRMED")


def _error(status, code):
    return HTTPException(
        status, detail={"code": code, "message": "股本依据暂不可读取。"}, headers=_HEADERS
    )


@router.get("/{instrument_id}/stock-share-evidence", response_model=None)
def stock_share_evidence(instrument_id: str, request: Request, response: Response):
    response.headers.update(_HEADERS)
    if instrument_id != INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    if request.query_params:
        raise _error(422, "INVALID_STOCK_SHARE_EVIDENCE_QUERY")
    try:
        engine = request.app.state.engine
        if engine is None:
            raise _error(503, "DATABASE_NOT_CONFIGURED")
        with pool_return_scope(engine):
            health = database_health(engine)
            if health.status != "ready":
                raise _error(
                    503,
                    "MIGRATIONS_REQUIRED"
                    if health.status == "schema_pending"
                    else "DATABASE_UNAVAILABLE",
                )
            with retained_context(engine.connect()) as opened:
                connection = opened.execution_options(isolation_level="REPEATABLE READ")
                with retained_context(connection.begin()):
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
                    with retained_context(Session(connection, autoflush=False)) as session:
                        value = reader.load_evidence(session, instrument_id)
        return value
    except storage.StockShareEvidenceStorageRejected as error:
        if error.code == "STOCK_SHARE_EVIDENCE_DISABLED":
            raise _error(403, error.code) from None
        raise _error(503, "STOCK_SHARE_EVIDENCE_STORAGE_UNAVAILABLE") from None
    except HTTPException:
        raise
    except Exception:
        raise _error(503, "STOCK_SHARE_EVIDENCE_STORAGE_UNAVAILABLE") from None
