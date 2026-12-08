"""Independent RR/read-only preview GET; no prediction writer or source activity."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.market.watchlist_routes import require_engine
from laicai.research.predictions import input_preview

router = APIRouter(prefix="/predictions", tags=["prediction-input-preview"])
ObservationId = Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")]


@router.get("/releases/{release_id}/input-preview")
def preview(
    release_id: UUID, strategy_observation_id: ObservationId, request: Request, response: Response
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    if (
        list(request.query_params.keys()) != ["strategy_observation_id"]
        or len(request.query_params.getlist("strategy_observation_id")) != 1
    ):
        raise HTTPException(
            422,
            detail={"code": "INVALID_INPUT_PREVIEW_QUERY", "message": "仅接受精确注册观察ID。"},
            headers={"Cache-Control": "no-store"},
        )
    try:
        engine = require_engine(request)
        with Session(engine, autoflush=False) as session, session.begin():
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            return input_preview.get_preview(session, str(release_id), strategy_observation_id)
    except HTTPException as error:
        raise HTTPException(
            error.status_code,
            detail=error.detail,
            headers={**(error.headers or {}), "Cache-Control": "no-store"},
        ) from None
    except input_preview.PreviewRejected as error:
        raise HTTPException(
            error.status,
            detail={"code": error.code, "message": "封存输入暂无法核对，请刷新当前观察。"},
            headers={"Cache-Control": "no-store"},
        ) from None
    except SQLAlchemyError:
        raise HTTPException(
            503,
            detail={
                "code": "INPUT_PREVIEW_STORAGE_UNAVAILABLE",
                "message": "封存输入存储暂不可用。",
            },
            headers={"Cache-Control": "no-store"},
        ) from None
    except Exception:
        raise HTTPException(
            503,
            detail={"code": "INPUT_PREVIEW_UNAVAILABLE", "message": "封存输入暂无法核对。"},
            headers={"Cache-Control": "no-store"},
        ) from None
