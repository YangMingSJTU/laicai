"""Closed exact-release directory GETs; no writers, source IO or financial replay."""

import re

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.execution import accounts
from laicai.platform.health import database_health
from laicai.research.strategies import release_result_views as views

router = APIRouter(prefix="/strategies/releases", tags=["strategy-release-results"])
ERRORS = {
    "RELEASE_RESULTS_INVALID_QUERY": 422,
    "RELEASE_RESULTS_INVALID_CONTEXT": 422,
    "RELEASE_RESULTS_INVALID_CURSOR": 422,
    "RELEASE_RESULTS_CONTEXT_CHANGED": 409,
    "RELEASE_RESULTS_REPORT_CHANGED": 409,
    "RELEASE_RESULTS_CAPACITY_EXCEEDED": 503,
    "RELEASE_RESULTS_STORAGE_INVALID": 503,
    "RELEASE_RESULTS_STORAGE_UNAVAILABLE": 503,
    "RELEASE_RESULTS_SCOPE_MISMATCH": 403,
    "RELEASE_RESULTS_SELECTION_MISMATCH": 403,
    "RELEASE_NOT_FOUND": 404,
    "BACKTEST_RUN_NOT_FOUND": 404,
    "FIXTURE_TEST_DATABASE_REQUIRED": 403,
    "DATABASE_NOT_CONFIGURED": 503,
    "DATABASE_UNAVAILABLE": 503,
}


def _error(status, code):
    if ERRORS.get(code) != status:
        status, code = 503, "RELEASE_RESULTS_STORAGE_UNAVAILABLE"
    return HTTPException(
        status,
        detail={"code": code, "message": "指定发布的目录暂不可读取；未更改策略、账户或报告。"},
        headers={"Cache-Control": "no-store"},
    )


def _query(request, release_id, *, account):
    pairs = list(request.query_params.multi_items())
    allowed = {"scope", "instrument_id", "limit", "context", "cursor"}
    if account:
        allowed.add("include_archived")
    query = dict(pairs)
    if (
        len(pairs) != len(query)
        or not set(query) <= allowed
        or not views._uuid(release_id)
        or query.get("scope") not in {"real", "fixture"}
        or not re.fullmatch(
            r"[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}", query.get("instrument_id", "")
        )
        or not re.fullmatch(r"[1-9][0-9]?", query.get("limit", "20"))
        or not 1 <= int(query.get("limit", "20")) <= 20
        or any(
            key in query and not views.TOKEN.fullmatch(query[key]) for key in ("context", "cursor")
        )
        or (account and query.get("include_archived", "false") not in {"true", "false"})
    ):
        raise _error(422, "RELEASE_RESULTS_INVALID_QUERY")
    if (query["scope"] == "fixture") != query["instrument_id"].startswith("TEST:"):
        raise _error(403, "RELEASE_RESULTS_SCOPE_MISMATCH")
    query["limit"] = int(query.get("limit", "20"))
    if account:
        query["include_archived"] = query.get("include_archived", "false") == "true"
    return query


def _read(request, response, action):
    response.headers["Cache-Control"] = "no-store"
    engine = request.app.state.engine
    if engine is None:
        raise _error(503, "DATABASE_NOT_CONFIGURED")
    try:
        if database_health(engine).status != "ready":
            raise _error(503, "DATABASE_UNAVAILABLE")
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                with Session(connection, autoflush=False) as session:
                    return action(session)
    except HTTPException:
        raise
    except views.ResultsRejected as error:
        raise _error(error.status, error.code) from None
    except accounts.AccountConflict as error:
        if error.code == "FIXTURE_TEST_DATABASE_REQUIRED":
            raise _error(403, error.code) from None
        raise _error(503, "RELEASE_RESULTS_STORAGE_INVALID") from None
    except Exception:
        raise _error(503, "RELEASE_RESULTS_STORAGE_UNAVAILABLE") from None


@router.get("/{release_id}/accounts")
def accounts_directory(release_id: str, request: Request, response: Response):
    query = _query(request, release_id, account=True)
    return _read(
        request, response, lambda session: views.account_directory(session, release_id, **query)
    )


@router.get("/{release_id}/backtests")
def backtests_directory(release_id: str, request: Request, response: Response):
    query = _query(request, release_id, account=False)
    return _read(
        request, response, lambda session: views.backtest_directory(session, release_id, **query)
    )


@router.get("/{release_id}/backtests/{run_id}")
def backtest_target(release_id: str, run_id: str, request: Request, response: Response):
    pairs = list(request.query_params.multi_items())
    query = dict(pairs)
    if (
        len(pairs) != len(query)
        or set(query) != {"scope", "instrument_id", "report_id"}
        or not views._uuid(release_id)
        or not views._uuid(run_id)
        or query.get("scope") not in {"real", "fixture"}
        or not re.fullmatch(
            r"[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}", query.get("instrument_id", "")
        )
        or not views._hash(query.get("report_id"))
    ):
        raise _error(422, "RELEASE_RESULTS_INVALID_QUERY")
    if (query["scope"] == "fixture") != query["instrument_id"].startswith("TEST:"):
        raise _error(403, "RELEASE_RESULTS_SCOPE_MISMATCH")
    return _read(
        request,
        response,
        lambda session: views.backtest_target(session, release_id, run_id, **query),
    )
