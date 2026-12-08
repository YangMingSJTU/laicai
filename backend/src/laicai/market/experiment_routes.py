"""Closed, uncached HTTP reads for explicitly selected market experiments."""

import re

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.execution import accounts
from laicai.market import experiment_views
from laicai.platform.health import database_health

router = APIRouter(prefix="/market-experiments", tags=["market-experiments"])
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_INSTRUMENT = re.compile(r"[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}\Z")


def _error(status, code):
    return HTTPException(
        status,
        detail={
            "code": code,
            "message": "所选实验暂不可读取，请核对选择或刷新；未更改账户与报告。",
        },
        headers={"Cache-Control": "no-store"},
    )


def _query(request, extra, *, account_id=None):
    pairs = list(request.query_params.multi_items())
    allowed = {"instrument_id", "scope", "include_archived", *extra}
    if any(key not in allowed for key, _ in pairs) or len(dict(pairs)) != len(pairs):
        raise _error(422, "INVALID_MARKET_EXPERIMENT_QUERY")
    query = dict(pairs)
    if (
        not _INSTRUMENT.fullmatch(query.get("instrument_id", ""))
        or query.get("scope") not in {"real", "fixture"}
        or query.get("include_archived", "false") not in {"true", "false"}
        or (account_id is not None and not _UUID.fullmatch(account_id))
        or (account_id is not None and not _UUID.fullmatch(query.get("release_id", "")))
    ):
        raise _error(422, "INVALID_MARKET_EXPERIMENT_QUERY")
    if query["scope"] == "fixture" and not query["instrument_id"].startswith("TEST:"):
        raise _error(403, "FIXTURE_TEST_INSTRUMENT_REQUIRED")
    if query["scope"] == "real" and query["instrument_id"].startswith("TEST:"):
        raise _error(403, "ACCOUNT_SCOPE_MISMATCH")
    query["include_archived"] = query.get("include_archived", "false") == "true"
    if "limit" in extra:
        value = query.get("limit", "20")
        if not re.fullmatch(r"[1-9][0-9]?", value) or not 1 <= int(value) <= 20:
            raise _error(422, "INVALID_MARKET_EXPERIMENT_QUERY")
        query["limit"] = int(value)
        if any(
            key in query and not re.fullmatch(r"[A-Za-z0-9_-]{1,2048}", query[key])
            for key in ("context", "cursor")
        ):
            raise _error(422, "INVALID_MARKET_EXPERIMENT_QUERY")
    if "report_id" in query and not _HASH.fullmatch(query["report_id"]):
        raise _error(422, "INVALID_MARKET_EXPERIMENT_QUERY")
    if "start_at" in extra and (
        ("start_at" in query) != ("end_at" in query)
        or ("start_at" in query and "report_id" not in query)
    ):
        raise _error(422, "INVALID_MARKET_EXPERIMENT_RANGE")
    for key in ("start_at", "end_at"):
        if key in query:
            try:
                # Match the existing exact-endpoint comparison parser; no day rounding.
                from laicai.execution import replay

                replay._timestamp(query[key])
            except (ValueError, TypeError, accounts.AccountConflict):
                raise _error(422, "INVALID_MARKET_EXPERIMENT_RANGE") from None
    return query


def _read(request, response, action):
    response.headers["Cache-Control"] = "no-store"
    engine = request.app.state.engine
    if engine is None:
        raise _error(503, "DATABASE_NOT_CONFIGURED")
    try:
        health = database_health(engine)
        if health.status != "ready":
            raise _error(
                503,
                "MIGRATIONS_REQUIRED"
                if health.status == "schema_pending"
                else "DATABASE_UNAVAILABLE",
            )
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                with Session(connection, autoflush=False) as session:
                    return action(session)
    except HTTPException:
        raise
    except accounts.AccountConflict as error:
        raise _error(error.status, error.code) from None
    except Exception:
        # No SQL, credentials, private URLs or arbitrary exception text in responses.
        raise _error(503, "MARKET_EXPERIMENT_STORAGE_UNAVAILABLE") from None


@router.get("")
def directory(request: Request, response: Response):
    query = _query(request, {"limit", "context", "cursor"})
    return _read(request, response, lambda session: experiment_views.directory(session, **query))


@router.get("/{account_id}/reports")
def reports(account_id: str, request: Request, response: Response):
    query = _query(request, {"release_id", "limit", "context", "cursor"}, account_id=account_id)
    return _read(
        request, response, lambda session: experiment_views.reports(session, account_id, **query)
    )


@router.get("/{account_id}")
def summary(account_id: str, request: Request, response: Response):
    query = _query(
        request, {"release_id", "report_id", "start_at", "end_at"}, account_id=account_id
    )
    return _read(
        request, response, lambda session: experiment_views.summary(session, account_id, **query)
    )
