"""Valuation reports are read-only; browser callers cannot supply prices or clocks."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from laicai.execution import valuation_service
from laicai.execution.account_routes import Scope, _query, call

router = APIRouter(prefix="/simulations/accounts", tags=["account-valuations"])


@router.get("/{account_id}/valuation-reports")
def get_reports(
    account_id: str,
    request: Request,
    response: Response,
    scope: Scope = "real",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
):
    _query(request, {"scope", "limit", "cursor"})
    return call(
        request,
        response,
        lambda session: valuation_service.history(
            session,
            account_id,
            scope=scope,
            limit=limit,
            cursor=cursor,
        ),
    )
