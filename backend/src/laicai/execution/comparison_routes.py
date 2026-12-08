"""Read fixed comparison reports; HTTP cannot trigger prices or recalculate history."""

from functools import partial
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response

from laicai.execution import comparison_exports, comparison_service
from laicai.execution.account_routes import Scope, _query, call
from laicai.execution.account_routes import _export_unavailable as export_unavailable
from laicai.platform import host_journal_export
from laicai.platform.host_journal_domain_exports import comparison_result

router = APIRouter(prefix="/simulations/accounts", tags=["account-comparisons"])


@router.get("/{account_id}/comparison-reports")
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
        lambda session: comparison_service.history(
            session, account_id, scope=scope, limit=limit, cursor=cursor
        ),
    )


@router.get("/{account_id}/comparison-reports/{report_id}")
def get_report(
    account_id: str,
    report_id: str,
    request: Request,
    response: Response,
    scope: Scope = "real",
    start_at: Annotated[str | None, Query(max_length=40)] = None,
    end_at: Annotated[str | None, Query(max_length=40)] = None,
):
    _query(request, {"scope", "start_at", "end_at"})
    return call(
        request,
        response,
        lambda session: comparison_service.detail(
            session, account_id, report_id, scope=scope, start_at=start_at, end_at=end_at
        ),
    )


@router.get("/{account_id}/comparison-reports/{report_id}/export")
def export_report(
    account_id: str,
    report_id: str,
    request: Request,
    response: Response,
    scope: Scope = "real",
    format: comparison_exports.ExportFormat = "csv",
    start_at: Annotated[str | None, Query(max_length=40)] = None,
    end_at: Annotated[str | None, Query(max_length=40)] = None,
):
    return host_journal_export.observe_export(
        request,
        "comparison.prepare_export",
        lambda: _prepare_comparison_export(
            account_id, report_id, request, response, scope, format, start_at, end_at
        ),
        partial(comparison_result, format=format),
        rejected=_export_rejected,
        unavailable=export_unavailable,
    )


def _prepare_comparison_export(
    account_id, report_id, request, response, scope, format, start_at, end_at
):
    _query(request, {"scope", "format", "start_at", "end_at"})
    state = request.app.state
    with host_journal_export.pool_read_guard(getattr(state, "engine", None), state):
        payload = call(
            request,
            response,
            lambda session: comparison_service.detail(
                session, account_id, report_id, scope=scope, start_at=start_at, end_at=end_at
            ),
            cleanup_state=state,
        )
    exported = comparison_exports.render(payload, format)
    prepared = Response(
        exported.content,
        media_type=exported.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{exported.filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Laicai-Report-Id": payload["report_id"],
            "X-Laicai-Pair-Id": payload["pair_id"],
            "X-Laicai-Range-Start": payload["start_at"],
            "X-Laicai-Range-End": payload["end_at"],
            "X-Laicai-Known-At": payload["known_at"],
            "X-Laicai-Published-At": payload["published_at"],
        },
    )
    return prepared, payload


def _export_rejected(error: HTTPException) -> bool:
    if type(error.detail) is not dict or type(error.detail.get("code")) is not str:
        return False
    return (error.status_code, error.detail.get("code")) in {
        (404, "ACCOUNT_NOT_FOUND"),
        (404, "COMPARISON_REPORT_NOT_FOUND"),
        (422, "INVALID_ACCOUNT_QUERY"),
        (422, "INVALID_ACCOUNT_SCOPE"),
        (422, "COMPARISON_RANGE_ENDPOINT_INVALID"),
        (403, "FIXTURE_TEST_DATABASE_REQUIRED"),
        (403, "ACCOUNT_SCOPE_MISMATCH"),
        (403, "BENCHMARK_ACCOUNT_READ_ONLY"),
        (409, "BENCHMARK_NOT_CONFIGURED"),
    }
