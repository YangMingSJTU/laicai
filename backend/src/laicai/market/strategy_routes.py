"""Closed, uncached GETs for explicit market strategy selection."""

import re

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market import strategy_views as views
from laicai.platform.health import database_health
from laicai.research.strategies.service import StrategyConflict

router = APIRouter(prefix="/market-strategies", tags=["market-strategies"])


def _error(status, code):
    return HTTPException(
        status,
        detail={
            "code": code,
            "message": "所选策略暂不可读取，请核对选择或刷新；未更改策略、账户或报告。",
        },
        headers={"Cache-Control": "no-store"},
    )


def _query(request, *, paged=False, release_id=None):
    pairs = list(request.query_params.multi_items())
    allowed = {"instrument_id", "scope", "include_archived"}
    if paged:
        allowed |= {"limit", "context", "cursor"}
    query = dict(pairs)
    if (
        len(query) != len(pairs)
        or any(key not in allowed for key in query)
        or not views._matches(views.INSTRUMENT, query.get("instrument_id"))
        or query.get("scope") not in ("real", "fixture")
        or query.get("include_archived", "false") not in ("true", "false")
        or (release_id is not None and not views._matches(views.UUID, release_id))
    ):
        raise _error(422, "INVALID_MARKET_STRATEGY_QUERY")
    if query["scope"] == "fixture" and not query["instrument_id"].startswith("TEST:"):
        raise _error(403, "FIXTURE_TEST_INSTRUMENT_REQUIRED")
    if query["scope"] == "real" and query["instrument_id"].startswith("TEST:"):
        raise _error(403, "STRATEGY_SCOPE_MISMATCH")
    query["include_archived"] = query.get("include_archived", "false") == "true"
    if paged:
        limit = query.get("limit", "20")
        if (
            re.fullmatch(r"[1-9][0-9]?", limit) is None
            or not 1 <= int(limit) <= 20
            or any(
                key in query and not views._matches(views.TOKEN, query[key])
                for key in ("context", "cursor")
            )
            or ("cursor" in query and "context" not in query)
        ):
            raise _error(422, "INVALID_MARKET_STRATEGY_QUERY")
        query["limit"] = int(limit)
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
    except StrategyConflict as error:
        raise _error(error.status, error.code) from None
    except Exception:
        raise _error(503, "MARKET_STRATEGY_STORAGE_UNAVAILABLE") from None


@router.get("")
def directory(request: Request, response: Response):
    query = _query(request, paged=True)
    return _read(request, response, lambda session: views.directory(session, **query))


@router.get("/{release_id}/observations")
def history(release_id: str, request: Request, response: Response):
    query = _query(request, paged=True, release_id=release_id)
    return _read(request, response, lambda session: views.history(session, release_id, **query))


@router.get("/{release_id}")
def summary(release_id: str, request: Request, response: Response):
    query = _query(request, release_id=release_id)
    return _read(request, response, lambda session: views.summary(session, release_id, **query))
