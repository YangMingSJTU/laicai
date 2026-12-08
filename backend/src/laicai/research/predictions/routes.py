"""Read-only prediction views; model inputs and retrospective issuance are not public writes."""

from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.market.watchlist_routes import require_engine
from laicai.platform import host_journal_export
from laicai.platform.host_journal_domain_exports import prediction_result
from laicai.research.predictions import engine as kernel
from laicai.research.predictions import export as prediction_export
from laicai.research.predictions import read_projection, service
from laicai.research.predictions.models import PredictionRecord

router = APIRouter(prefix="/predictions", tags=["prediction-evaluation"])
PredictionId = Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]
ContextToken = Annotated[str, Query(min_length=1, max_length=2048)]
OptionalToken = Annotated[str | None, Query(min_length=1, max_length=2048)]
PageLimit = Annotated[int, Query(ge=1, le=100)]


def call(request: Request, response: Response, action: Callable, *, cleanup_state=None):
    response.headers["Cache-Control"] = "no-store"
    engine = require_engine(request)
    try:
        if cleanup_state is None:
            with Session(engine) as session, session.begin():
                return action(session)
        with (
            host_journal_export.managed_context(Session(engine), cleanup_state) as session,
            host_journal_export.managed_context(session.begin(), cleanup_state),
        ):
            return action(session)
    except (service.PredictionConflict, kernel.PredictionRejected) as error:
        raise HTTPException(
            getattr(error, "status", 409),
            detail={
                "code": error.code,
                "message": {
                    "PREDICTION_TARGET_REQUIRED": "此版本未定义预测目标；趋势观察不计入命中率。",
                    "DERIVED_EXPORT_NOT_ALLOWED": "此来源的衍生预测导出权限尚未核验。",
                    "CONTEXT_MISMATCH": "记录与当前统计上下文不同，请刷新此区块。",
                    "INVALID_CONTEXT": "统计上下文无效，请刷新此区块。",
                    "CURSOR_CONTEXT_MISMATCH": "此分页不属于当前统计上下文，请刷新此区块。",
                    "EVALUATION_VERSION_UNAVAILABLE": (
                        "当前评估制品与原预测不一致，旧结果保留，不能替换算法。"
                    ),
                    "PREDICTION_CONTRACT_UNAVAILABLE": (
                        "原预测不属于当前完整合同；原记录保留，不补填用途复核。"
                    ),
                }.get(error.code, "预测记录暂无法读取，请检查版本和筛选条件。"),
            },
        ) from None
    except (SQLAlchemyError, ValidationError):
        raise HTTPException(
            503,
            detail={
                "code": "PREDICTION_STORAGE_UNAVAILABLE",
                "message": "预测存储暂不可用，请稍后重试。",
            },
        ) from None


@router.get("/releases/{release_id}")
def release_page(
    release_id: UUID,
    request: Request,
    response: Response,
    scope: Literal["formal", "backfill"] = "formal",
    context: OptionalToken = None,
    cursor: OptionalToken = None,
    limit: PageLimit = 20,
) -> dict:
    return call(
        request,
        response,
        lambda session: service.page(
            session, str(release_id), scope=scope, context=context, cursor=cursor, limit=limit
        ),
    )


@router.get("/{prediction_id}/evaluations")
def evaluations(
    prediction_id: PredictionId,
    request: Request,
    response: Response,
    context: ContextToken,
    cursor: OptionalToken = None,
    limit: PageLimit = 20,
) -> dict:
    return call(
        request,
        response,
        lambda session: service.evaluation_page(
            session, prediction_id, context=context, cursor=cursor, limit=limit
        ),
    )


def check_export_permissions(session, record, latest, *, as_of: datetime | None = None) -> dict:
    projection = read_projection.row_projections(
        session,
        [record],
        {record.id: latest} if latest is not None else {},
        as_of=as_of or read_projection.utc_now(),
        derived_approvals=service.REAL_DERIVED_EXPORT_APPROVALS,
    )[record.id]
    if not projection["export_permission"]["allowed"]:
        raise service.PredictionConflict("DERIVED_EXPORT_NOT_ALLOWED", 403)
    return projection


@router.get("/{prediction_id}/export")
def export(
    prediction_id: PredictionId,
    request: Request,
    response: Response,
    context: ContextToken,
    format: Literal["json", "csv"] = "json",
) -> Response:
    def read(session):
        record = session.get(PredictionRecord, prediction_id)
        if record is None:
            raise service.PredictionConflict("PREDICTION_NOT_FOUND", 404)
        service.frozen_prediction(record)
        data, token = service.context_for(session, record.release_id, record.kind, context)
        if (
            session.scalar(service.visible_query(data).where(PredictionRecord.id == prediction_id))
            is None
        ):
            raise service.PredictionConflict("PREDICTION_NOT_IN_CONTEXT", 422)
        latest = service.latest_evaluations(session, data).get(record.id)
        as_of = datetime.fromisoformat(data["as_of"])
        projection = check_export_permissions(session, record, latest, as_of=as_of)

        return {
            "report_context": token,
            "as_of": data["as_of"],
            "unit": "price_return=ratio;weights=ratio",
            "record": {**service.row_dict(record, latest, as_of), **projection},
        }

    def prepare():
        state = request.app.state
        with host_journal_export.pool_read_guard(getattr(state, "engine", None), state):
            payload = call(request, response, read, cleanup_state=state)
        exported = prediction_export.render(payload, format)
        return (
            Response(
                exported.content,
                media_type=exported.media_type,
                headers={
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                    "Content-Disposition": f'attachment; filename="{exported.filename}"',
                },
            ),
            payload,
        )

    return host_journal_export.observe_export(
        request,
        "prediction.prepare_export",
        prepare,
        partial(prediction_result, format=format),
        rejected=_export_rejected,
        unavailable=_export_unavailable,
    )


def _export_rejected(error: HTTPException) -> bool:
    if type(error.detail) is not dict or type(error.detail.get("code")) is not str:
        return False
    return (error.status_code, error.detail.get("code")) in {
        (404, "PREDICTION_NOT_FOUND"),
        (404, "RELEASE_NOT_FOUND"),
        (422, "INVALID_CONTEXT"),
        (422, "CONTEXT_MISMATCH"),
        (422, "PREDICTION_NOT_IN_CONTEXT"),
        (422, "INVALID_SCOPE"),
        (403, "DERIVED_EXPORT_NOT_ALLOWED"),
        (403, "FIXTURE_TEST_DATABASE_REQUIRED"),
        (403, "REAL_IDENTITY_REQUIRED"),
    }


def _export_unavailable() -> HTTPException:
    return HTTPException(
        503,
        detail={
            "code": "PREDICTION_STORAGE_UNAVAILABLE",
            "message": "预测存储暂不可用，请稍后重试。",
        },
    )
