"""Read-only independent baseline; no public creation, orders or evidence upload."""

from fastapi import APIRouter, Request, Response

from laicai.execution import benchmark_views
from laicai.execution.account_routes import Scope, _query, call

router = APIRouter(prefix="/simulations/accounts", tags=["account-benchmark"])


@router.get("/{account_id}/benchmark")
def get_benchmark(account_id: str, request: Request, response: Response, scope: Scope = "real"):
    _query(request, {"scope"})
    return call(
        request, response, lambda session: benchmark_views.detail(session, account_id, scope=scope)
    )
