"""Read-only company action details; no client terms, clocks or approval upload."""

from fastapi import APIRouter, Request, Response

from laicai.execution import corporate_views
from laicai.execution.account_routes import Scope, _query, call

router = APIRouter(prefix="/simulations/accounts", tags=["account-corporate-actions"])


@router.get("/{account_id}/corporate-actions")
def get_actions(account_id: str, request: Request, response: Response, scope: Scope = "real"):
    _query(request, {"scope"})
    return call(
        request, response, lambda session: corporate_views.detail(session, account_id, scope=scope)
    )
