"""Local strategy configuration APIs. No route evaluates code, queues tasks or trades."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.market.watchlist_routes import verify_write_origin
from laicai.platform.health import database_health
from laicai.research.strategies import observation_views, overview_views, service
from laicai.research.strategies.models import (
    StrategyDraft,
    StrategyRelease,
    StrategyReleaseVisibility,
)
from laicai.research.strategies.schemas import (
    CopyRelease,
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    UpdateDraft,
    VisibilityCommand,
)

router = APIRouter(prefix="/strategies", tags=["strategy-lifecycle"])
WRITES = [Depends(verify_write_origin)]


def _overview_error(status, code):
    return HTTPException(
        status,
        detail={
            "code": code,
            "message": (
                "版本过多，请按市场、品种或算法收窄筛选后重新读取。"
                if code == "OVERVIEW_CAPACITY_EXCEEDED"
                else "策略运行总览暂不可读取；未更改策略、账户或调度。"
            ),
        },
        headers={"Cache-Control": "no-store"},
    )


def overview_read(request, response, action):
    response.headers["Cache-Control"] = "no-store"
    engine = request.app.state.engine
    if engine is None:
        raise _overview_error(503, "DATABASE_NOT_CONFIGURED")
    try:
        health = database_health(engine)
        if health.status != "ready":
            raise _overview_error(
                503,
                "MIGRATIONS_REQUIRED"
                if health.status == "schema_pending"
                else (
                    "DATABASE_NOT_CONFIGURED"
                    if health.status == "not_configured"
                    else "DATABASE_UNAVAILABLE"
                ),
            )
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                with Session(connection, autoflush=False) as session:
                    return action(session)
    except HTTPException:
        raise
    except service.StrategyConflict as error:
        raise _overview_error(error.status, error.code) from None
    except Exception:
        raise _overview_error(503, "STRATEGY_OVERVIEW_UNAVAILABLE") from None


@router.get("/overview")
def get_overview(request: Request, response: Response):
    try:
        filters = overview_views.parse_filters(request.query_params)
    except service.StrategyConflict as error:
        raise _overview_error(error.status, error.code) from None
    return overview_read(
        request, response, lambda session: overview_views.overview(session, filters)
    )


def call(request: Request, response: Response, action: Callable[[Session], dict]) -> dict:
    response.headers["Cache-Control"] = "no-store"
    engine = request.app.state.engine
    health = database_health(engine)
    if health.status != "ready":
        raise HTTPException(
            503,
            detail={
                "code": health.reason_code,
                "message": "策略存储暂不可用，请检查数据库与迁移。",
            },
        )
    try:
        with Session(engine) as session, session.begin():
            return action(session)
    except service.StrategyConflict as error:
        detail = {
            "code": error.code,
            "message": {
                "REVISION_CONFLICT": "该草稿或运行意图已被修改，请重新载入后比较，不能覆盖。",
                "IDEMPOTENCY_CONFLICT": "此操作标识已用于不同请求，请确认本次操作。",
                "VALIDATION_REQUIRED": "发布前请重新校验当前草稿。",
                "DRAFT_INVALID": "当前草稿不符合发布条件。",
                "DRAFT_NOT_FOUND": "草稿不存在。",
                "RELEASE_NOT_FOUND": "发布版本不存在。",
                "INVALID_OBSERVATION_CONTEXT": "观察上下文无效，请刷新观察区块。",
                "OBSERVATION_CONTEXT_MISMATCH": "观察上下文不属于当前版本，请刷新观察区块。",
                "CURSOR_CONTEXT_MISMATCH": "分页不属于当前观察上下文，请刷新观察区块。",
                "STRATEGY_OBSERVATION_STORAGE_INVALID": "观察记录校验未通过，暂时不能展示。",
            }.get(error.code, "策略操作未完成。"),
        }
        if error.revision is not None:
            detail["current_revision"] = error.revision
        raise HTTPException(error.status, detail=detail) from None
    except (SQLAlchemyError, ValidationError):
        raise HTTPException(
            503,
            detail={
                "code": "STRATEGY_STORAGE_UNAVAILABLE",
                "message": "暂时无法读取或保存策略，请稍后重试。",
            },
        ) from None


@router.get("/templates")
def get_templates(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {"items": service.templates()}


@router.get("/drafts")
def list_drafts(
    request: Request,
    response: Response,
    algorithm_id: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> dict:
    def read(session):
        query = select(StrategyDraft)
        if algorithm_id:
            query = query.where(StrategyDraft.config["algorithm_id"].astext == algorithm_id)
        rows = session.scalars(
            query.order_by(StrategyDraft.updated_at.desc(), StrategyDraft.id).limit(limit)
        )
        return {"items": [service.draft_dict(item) for item in rows]}

    return call(request, response, read)


@router.post("/drafts", dependencies=WRITES)
def create_draft(body: CreateDraft, request: Request, response: Response) -> dict:
    return call(request, response, lambda session: service.create_draft(session, body))


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: str, request: Request, response: Response) -> dict:
    return call(
        request, response, lambda session: service.draft_dict(service.get_draft(session, draft_id))
    )


@router.patch("/drafts/{draft_id}", dependencies=WRITES)
def update_draft(draft_id: str, body: UpdateDraft, request: Request, response: Response) -> dict:
    return call(request, response, lambda session: service.update_draft(session, draft_id, body))


@router.post("/drafts/{draft_id}/validate", dependencies=WRITES)
def validate_draft(
    draft_id: str, body: RevisionCommand, request: Request, response: Response
) -> dict:
    return call(request, response, lambda session: service.validate_draft(session, draft_id, body))


@router.post("/drafts/{draft_id}/publish", dependencies=WRITES)
def publish_draft(
    draft_id: str, body: RevisionCommand, request: Request, response: Response
) -> dict:
    return call(request, response, lambda session: service.publish_draft(session, draft_id, body))


@router.get("/releases")
def list_releases(
    request: Request,
    response: Response,
    draft_id: Annotated[str | None, Query(max_length=36)] = None,
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> dict:
    def read(session):
        query = select(StrategyRelease).join(
            StrategyReleaseVisibility, StrategyReleaseVisibility.release_id == StrategyRelease.id
        )
        if not include_archived:
            query = query.where(StrategyReleaseVisibility.archived.is_(False))
        if draft_id:
            query = query.where(StrategyRelease.draft_id == draft_id)
        rows = session.scalars(
            query.order_by(StrategyRelease.published_at.desc(), StrategyRelease.id).limit(limit)
        )
        return {"items": [service.release_dict(session, item) for item in rows]}

    return call(request, response, read)


@router.get("/releases/{release_id}")
def get_release(release_id: str, request: Request, response: Response) -> dict:
    return call(
        request,
        response,
        lambda session: service.release_dict(session, service.get_release(session, release_id)),
    )


@router.get("/releases/{release_id}/runtime")
def get_release_runtime(release_id: str, request: Request, response: Response) -> dict:
    return call(request, response, lambda session: observation_views.runtime(session, release_id))


@router.get("/releases/{release_id}/observations")
def get_release_observations(
    release_id: str,
    request: Request,
    response: Response,
    context: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    return call(
        request,
        response,
        lambda session: observation_views.page(
            session, release_id, context=context, cursor=cursor, limit=limit
        ),
    )


@router.post("/releases/{release_id}/copy", dependencies=WRITES)
def copy_release(release_id: str, body: CopyRelease, request: Request, response: Response) -> dict:
    return call(request, response, lambda session: service.copy_release(session, release_id, body))


@router.put("/releases/{release_id}/visibility", dependencies=WRITES)
def update_visibility(
    release_id: str,
    body: VisibilityCommand,
    request: Request,
    response: Response,
) -> dict:
    return call(
        request, response, lambda session: service.change_visibility(session, release_id, body)
    )


@router.get("/instances/{release_id}")
def get_instance(release_id: str, request: Request, response: Response) -> dict:
    def read(session):
        release = service.get_release(session, release_id)
        return service.effective_instance_dict(session, release)

    return call(request, response, read)


@router.put("/instances/{release_id}", dependencies=WRITES)
def update_instance(
    release_id: str, body: InstanceCommand, request: Request, response: Response
) -> dict:
    return call(
        request, response, lambda session: service.change_instance(session, release_id, body)
    )
